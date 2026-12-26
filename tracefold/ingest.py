"""OTLP/JSON subset: one request and sequential execute_tool spans per trace."""

import json
from collections import defaultdict


def _normalize(spans):
    row = {"id": spans[0]["traceId"], "observations": []}
    end = -1
    for span in sorted(spans, key=lambda s: int(s["startTimeUnixNano"])):
        if span.get("status", {}).get("code") in (2, "2", "STATUS_CODE_ERROR"):
            return None
        attrs = {a["key"]: a["value"].get("stringValue") for a in span.get("attributes", [])}
        if "tracefold.input" in attrs:
            if "input" in row:
                return None
            row.update(input=attrs["tracefold.input"], output=attrs["tracefold.output"])
        if (
            "gen_ai.tool.name" not in attrs
            and attrs.get("gen_ai.operation.name") != "execute_tool"
            and not span["name"].startswith("execute_tool")
        ):
            continue
        start = int(span["startTimeUnixNano"])
        if start < end or int(span["endTimeUnixNano"]) <= start:
            return None
        end = int(span["endTimeUnixNano"])
        row["observations"].append(
            {
                "type": "TOOL",
                "name": attrs["gen_ai.tool.name"],
                "input": json.loads(attrs["gen_ai.tool.call.arguments"]),
                "output": json.loads(attrs["gen_ai.tool.call.result"]),
            }
        )
    return row if "input" in row and row["observations"] else None


def otlp(batch):
    groups = defaultdict(list)
    for resource in batch["resourceSpans"]:
        for scope in resource["scopeSpans"]:
            for span in scope["spans"]:
                groups[span["traceId"]].append(span)
    rows = []
    for spans in groups.values():
        try:
            row = _normalize(spans)
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
        if row:
            rows.append(row)
    return rows
