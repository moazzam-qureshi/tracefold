"""Read-only MCP adapter for a single replay, with an independent source-side log."""

import json
import re
import sys
from contextlib import closing
from http.client import HTTPSConnection
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

app = FastMCP("public_metadata")
read = ToolAnnotations(readOnlyHint=True, destructiveHint=False)


# Fixed hosts and paths, no credentials or redirects. Only the two values
# returned by the PR and tag requests may reach the comparison endpoint.
REPO = "astral-sh/uv"
GITHUB = "api.github.com"
PREFIX = "/repos/" + REPO
observed = {}


def get(host, path):
    with closing(HTTPSConnection(host, timeout=7)) as connection:
        connection.request("GET", path, headers={"User-Agent": "TracefoldPublicMetadata/1"})
        reply = connection.getresponse()
        if reply.status != 200:
            raise ValueError(f"{host}: HTTP {reply.status}")
        return json.loads(reply.read(8 * 1024 * 1024))


def checked(value, pattern):
    if not re.fullmatch(pattern, value):
        raise ValueError("unsupported public identifier")
    return value


def refresh(name, args):
    if name == "pypi_latest" and args == {"package": "uv"}:
        release = get("pypi.org", "/pypi/uv/json")
        if release["info"]["yanked"] or not any(not f["yanked"] for f in release["urls"]):
            raise ValueError("no stable release")
        return {"version": checked(release["info"]["version"], r"[0-9]+\.[0-9]+\.[0-9]+")}
    if name == "pull_request" and args == {"repo": REPO, "number": "24198"}:
        pr = get(GITHUB, PREFIX + "/pulls/24198")
        if not pr["merged"] or pr["number"] != 24198:
            raise ValueError("expected a merged pull request")
        return {"merge_sha": checked(pr["merge_commit_sha"], "[0-9a-f]{40}")}
    if name == "tag_commit" and args == {"repo": REPO, "tag": observed["version"]}:
        tag = get(GITHUB, PREFIX + "/git/ref/tags/" + args["tag"])
        if tag["ref"] != "refs/tags/" + args["tag"] or tag["object"]["type"] != "commit":
            raise ValueError("expected a lightweight commit tag")
        return {"sha": checked(tag["object"]["sha"], "[0-9a-f]{40}")}
    if name == "compare" and args == dict(
        repo=REPO, base=observed["merge_sha"], head=observed["sha"]
    ):
        path = PREFIX + f"/compare/{args['base']}...{args['head']}?per_page=1"
        data = get(GITHUB, path)
        if data["base_commit"]["sha"] != args["base"] or data["status"] not in {
            "ahead",
            "behind",
            "identical",
            "diverged",
        }:
            raise ValueError("invalid comparison")
        for field in ("ahead_by", "behind_by"):
            if type(data[field]) is not int or data[field] < 0:
                raise ValueError("invalid count")
        return {key: data[key] for key in ("status", "ahead_by", "behind_by")}
    raise ValueError("outside the uv #24198 refresh scope")


def lookup(name, **args):
    tool = "web__" + name
    if sys.argv[1:] == ["--refresh"] and Path("refresh").exists():
        result = refresh(name, args)
        observed.update(result)
    else:
        rows = json.loads(Path("reads.json").read_text())
        (result,) = [row["result"] for row in rows if row["read"] == tool and row["args"] == args]
    with Path("audit.jsonl").open("a") as out:
        print(json.dumps(dict(read=tool, args=args, result=result)), file=out)
    return result


@app.tool(annotations=read)
def pypi_latest(package: str) -> dict:
    """Return the default stable PyPI version."""
    return lookup("pypi_latest", package=package)


@app.tool(annotations=read)
def pull_request(repo: str, number: str) -> dict:
    """Look up a merged GitHub pull request by owner/repository and number."""
    return lookup("pull_request", repo=repo, number=number)


@app.tool(annotations=read)
def tag_commit(repo: str, tag: str) -> dict:
    """Resolve a numeric release tag to a commit."""
    return lookup("tag_commit", repo=repo, tag=tag)


@app.tool(annotations=read)
def compare(repo: str, base: str, head: str) -> dict:
    """Describe head relative to base using GitHub's compare API."""
    return lookup("compare", repo=repo, base=base, head=head)


if __name__ == "__main__":
    app.run(transport="stdio")
